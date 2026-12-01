"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowUpRight, Layers3, ShieldCheck, X } from "lucide-react";
import { useState } from "react";
import { useDomainQuery } from "@/lib/use-reporting-api";
import { openQcSpace } from "./qc-spaces";
import { AskQc, QcBreadcrumb, QcFrame, QcIcon, QcState, QcTag } from "./QcFrame";
import { qcCaseContext } from "./qc-chat-context";
import { caseFilter, caseHref, isDemoCase, QC_DOMAIN, signalValue, text, type QcRow } from "./qc-model";
import { QcReleaseDetail } from "./QcReleaseDetail";
import styles from "./QcWorkspace.module.css";

type DetailTab = "signals" | "evidence" | "history" | "context";
const TABS: readonly [DetailTab, string][] = [["signals", "Signals"], ["evidence", "Source evidence"], ["history", "Related findings"], ["context", "Decision context"]];

export function QcDetail({ decision = false }: Readonly<{ decision?: boolean }>) {
  const params = useSearchParams();
  const id = params.get("id") ?? "QC-001";
  if (!decision && !isDemoCase(id)) return <QcReleaseDetail key={id} batch={id} evidence={params.get("evidence") ?? undefined} product={params.get("product") ?? undefined} />;
  return <QcCaseDetail key={`${id}-${decision}`} id={id} decision={decision} />;
}

function QcCaseDetail({ id, decision }: Readonly<{ id: string; decision: boolean }>) {
  const router = useRouter();
  const cases = useDomainQuery(QC_DOMAIN, { dataset: "exceptions", filters: caseFilter(id) });
  const signals = useDomainQuery(QC_DOMAIN, { dataset: "signals", filters: caseFilter(id) });
  const evidence = useDomainQuery(QC_DOMAIN, { dataset: "evidence", filters: caseFilter(id) });
  const history = useDomainQuery(QC_DOMAIN, { dataset: "history", filters: caseFilter(id), order: ["Date"] });
  const context = useDomainQuery(QC_DOMAIN, { dataset: "decision_context", filters: caseFilter(id), order: ["Sequence"] });
  const options = useDomainQuery(QC_DOMAIN, { dataset: "decision_options", filters: caseFilter(id) });
  const [tab, setTab] = useState<DetailTab>(decision ? "context" : "signals");
  const [contextIndex, setContextIndex] = useState(0);
  const [record, setRecord] = useState<QcRow | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>();
  const row = cases.data?.rows[0];
  const queries = [cases, signals, evidence, history, context, options];
  const error = actionError ?? queries.find(q => q.error)?.error;
  const evidenceRows = evidence.data?.rows ?? [];
  const verified = evidenceRows.filter(r => r.Status === "Verified").length;
  const currentContext = context.data?.rows[contextIndex];
  const open = async () => {
    if (!row) return;
    setBusy(true); setActionError(undefined);
    try { const canvas = await openQcSpace(id, text(row, "Title")); router.push(`/qc/spaces?canvas=${encodeURIComponent(canvas.id)}`); }
    catch (err) { setActionError(err); } finally { setBusy(false); }
  };
  return <QcFrame>
    <QcBreadcrumb title={decision ? "Decision context" : "Exception detail"} parent={decision ? { href: caseHref("exception", id), label: "Exception detail" } : undefined} />
    <QcState error={error} loading={cases.isLoading} retry={() => { setActionError(undefined); queries.forEach(q => void q.mutate()); }} />
    {!cases.isLoading && !cases.error && !row && <div className={styles.empty}>This exception does not exist. <Link href="/qc" className={styles.textLink}>Return to Dashboard</Link></div>}
    {row && <>
      <section className={styles.hero}>
        <div className={styles.overviewLabel}><QcIcon name="sparkle" />{text(row, "Kind")} overview · {id} · {text(row, "Site")}</div>
        <h1 className={styles.title}>{text(row, "Title")}: <span className={styles.lotTitle}>{text(row, "Lot Number")}</span></h1>
        <p className={styles.description}>{text(row, "Summary")}</p>
        <div className={styles.heroMeta}>
          <QcTag value={text(row, "Severity")} /><span className={styles.tag}>{text(row, "Product")}</span>
          <span className={styles.tag}><ShieldCheck size={14} />{verified} / {evidenceRows.length} evidence items verified</span>
          <AskQc context={qcCaseContext(row, "Case detail", { signals: signals.data?.rows, evidence: evidenceRows })} />
          <button disabled={busy} className={styles.textLink} onClick={() => void open()}><Layers3 size={15} />{busy ? "Opening…" : "Explore in Spaces"}<ArrowUpRight size={14} /></button>
        </div>
      </section>
      <div className={styles.factStrip}>
        <div><span>Observed {text(row, "Metric").toLowerCase()}</span><strong>{text(row, "Actual")} <small>{text(row, "Unit")}</small></strong></div>
        <div><span>Expected</span><strong>{row["Lower Limit"] === row["Upper Limit"] ? text(row, "Lower Limit") : `${text(row, "Lower Limit")}–${text(row, "Upper Limit")}`} <small>{text(row, "Unit")}</small></strong></div>
        <div data-risk={Number(row["Shortfall Days"]) > 0}><span>{Number(row["Shortfall Days"]) > 0 ? "Projected supply gap" : "Supply headroom"}</span><strong>{Math.abs(Number(row["Shortfall Days"]))} <small>days</small></strong><span>{text(row, "Days of Cover")}d cover · {text(row, "Days to Release")}d to release</span></div>
        <div><span>Decision owner</span><strong className={styles.ownerName}>{text(row, "Owner")}</strong><span>Review due {text(row, "Decision Due")}</span></div>
      </div>
      <div className={styles.split}>
        <section className={styles.card}>
          <div className={styles.tabs} role="tablist" aria-label="Exception investigation">{TABS.map(([key, label]) => <button key={key} id={`qc-tab-${key}`} role="tab" aria-selected={tab === key} aria-controls="qc-detail-panel" onClick={() => { setTab(key); setRecord(null); }}>{label}{key === "evidence" && <span>{evidenceRows.length}</span>}</button>)}</div>
          <div id="qc-detail-panel" role="tabpanel" aria-labelledby={`qc-tab-${tab}`} className={styles.detailPanel}>
            <div className={styles.panelHeading}><div><h2 className={styles.sectionTitle}>{TABS.find(([key]) => key === tab)?.[1]}</h2><p className={styles.hint}>{tab === "signals" ? "The observations behind this exception. Open a source record to inspect it." : tab === "evidence" ? "Verification status and accountable owners for this case." : tab === "history" ? "Related findings do not establish a common root cause." : "The rule, supporting facts and uncertainty behind this decision."}</p></div><AskQc context={qcCaseContext(row, tab, { records: tab === "signals" ? signals.data?.rows : tab === "evidence" ? evidenceRows : tab === "history" ? history.data?.rows : context.data?.rows, selectedRecord: record })} /></div>
            {tab === "signals" && <QcTable rows={signals.data?.rows ?? []} columns={["Element", "Current Value", "Expected Value", "Variation", "Evidence State", "Source Record"]} onRecord={setRecord} />}
            {tab === "evidence" && <QcTable rows={evidenceRows} columns={["Evidence Item", "Source System", "Source Record", "Status", "Owner"]} onRecord={setRecord} />}
            {tab === "history" && <QcTable rows={history.data?.rows ?? []} columns={["Date", "Record", "Finding", "Outcome"]} onRecord={setRecord} />}
            {tab === "context" && <div className={styles.contextBody}>
              <div className={styles.contextSteps} role="group" aria-label="Decision questions">{(context.data?.rows ?? []).map((c, i) => <button key={text(c, "Sequence")} aria-pressed={i === contextIndex} onClick={() => setContextIndex(i)}>{text(c, "Question")}</button>)}</div>
              {currentContext && <div className={styles.contextAnswer}><h3>{text(currentContext, "Question")}</h3><p>{text(currentContext, "Detail")}</p><span className={styles.hint}>Basis: {text(currentContext, "Basis")}</span></div>}
              <h3 className={styles.sectionTitle}>Options for human review</h3><div className={styles.optionGrid}>{(options.data?.rows ?? []).map(o => <article key={text(o, "Option")} className={styles.option}><h4>{text(o, "Option")}</h4><p>{text(o, "Trade-off")}</p><span className={styles.hint}>Owner: {text(o, "Owner")}</span></article>)}</div>
            </div>}
          </div>
          <div className={styles.analysisLink}><div><Layers3 size={19} /><span><strong>Explore the underlying data</strong><small>Trends, comparisons and charts open together in Spaces.</small></span></div><button className={styles.button} disabled={busy} onClick={() => void open()}>Open in Spaces<ArrowUpRight size={14} /></button></div>
        </section>
        <aside className={styles.stack} aria-label="Decision support">
          {record ? <section className={styles.card}><div className={styles.cardHeader}><h2 className={styles.sectionTitle}>Source record</h2><button className={styles.iconButton} aria-label="Close source record" onClick={() => setRecord(null)}><X size={16} /></button></div><div className={styles.cardBody}><strong className={styles.recordId}>{text(record, "Source Record") === "—" ? text(record, "Record") : text(record, "Source Record")}</strong><dl>{Object.entries(record).filter(([key]) => !["Exception ID", "As Of", "Source Record", "Record"].includes(key)).map(([key, value]) => <div className={styles.fact} key={key}><dt>{key}</dt><dd>{String(value ?? "—")}</dd></div>)}</dl></div></section> : <>
            <section className={`${styles.card} ${styles.nextDecision}`}><div className={styles.cardHeader}><div><span className={styles.hint}>Next decision</span><h2 className={styles.cardTitle}>{text(row, "Status")}</h2></div><QcTag value={text(row, "Severity")} /></div><div className={styles.cardBody}><p>{text(row, "Recommendation")}</p><div className={styles.decisionOwner}><span className={styles.avatar}>{text(row, "Owner").split(" ").map(n => n[0]).join("")}</span><span>{text(row, "Owner")}<small>Review due {text(row, "Decision Due")}</small></span></div><AskQc label="Draft a decision brief" context={qcCaseContext(row, "Decision brief", { options: options.data?.rows, decisionContext: context.data?.rows })} draft="Draft a short decision brief with options, trade-offs and missing evidence. Cite source records. Do not execute or approve anything." /></div></section>
            <section className={styles.card}><div className={styles.cardBody}><div className={styles.overviewLabel}><QcIcon name="sparkle" />Keep in view</div><p className={styles.uncertainty}>{text(row, "Uncertainty")}</p><span className={styles.hint}>Synthetic QC scenario · Nothing is assigned or approved here.</span></div></section>
          </>}
        </aside>
      </div>
    </>}
  </QcFrame>;
}

export function QcTable({ rows, columns, onRecord }: Readonly<{ rows: QcRow[]; columns: string[]; onRecord?: (row: QcRow) => void }>) {
  return <div className={styles.tableWrap} tabIndex={0} role="region" aria-label="Scrollable evidence table"><table className={styles.table}><thead><tr>{columns.map(c => <th key={c}>{c}</th>)}</tr></thead><tbody>{rows.map((r, i) => <tr key={i}>{columns.map(c => <td key={c}>{["Status", "Evidence State"].includes(c) ? <QcTag value={text(r, c)} /> : c === "Current Value" ? signalValue(r) : ["Source Record", "Record"].includes(c) && onRecord ? <button className={styles.sourceLink} onClick={() => onRecord(r)} aria-label={`Inspect source record ${text(r, c)}`}>{text(r, c)}<ArrowUpRight size={11} /></button> : text(r, c)}</td>)}</tr>)}</tbody></table>{!rows.length && <div className={styles.empty}>No records returned.</div>}</div>;
}
