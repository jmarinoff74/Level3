"use client";

import Link from "next/link";
import { ArrowUpRight, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { useDomainDatasets, useDomainQuery } from "@/lib/use-reporting-api";
import { AskQc, QcFrame, QcIcon, QcState, QcTag } from "./QcFrame";
import { qcCaseContext } from "./qc-chat-context";
import { caseHref, QC_DOMAIN, scopedCases, signalValue, text, type QcRow } from "./qc-model";
import { QcReleaseHome } from "./QcReleaseHome";
import styles from "./QcWorkspace.module.css";

/** Live ODBR release risk where the Databricks MCP is configured; the curated demo cases otherwise. */
export function QcHome() {
  const datasets = useDomainDatasets(QC_DOMAIN);
  if (!datasets.data && datasets.error) return <QcFrame><QcState error={datasets.error} message="QC dashboard data could not be loaded." retry={() => void datasets.mutate()} /></QcFrame>;
  if (datasets.isLoading) return <QcFrame><QcState loading /></QcFrame>;
  return datasets.data?.some(d => d.name === "release_exceptions") ? <QcReleaseHome /> : <QcDemoHome />;
}

function QcDemoHome() {
  const cases = useDomainQuery(QC_DOMAIN, { dataset: "exceptions" });
  const signals = useDomainQuery(QC_DOMAIN, { dataset: "signals" });
  const evidence = useDomainQuery(QC_DOMAIN, { dataset: "evidence" });
  const [site, setSite] = useState("");
  const rows = scopedCases(cases.data?.rows ?? [], site);
  const sites = [...new Set((cases.data?.rows ?? []).map(r => text(r, "Site")))];
  const ids = new Set(rows.map(r => r["Exception ID"]));
  const scopedEvidence = (evidence.data?.rows ?? []).filter(r => ids.has(r["Exception ID"]));
  const gaps = scopedEvidence.filter(r => r.Status !== "Verified");
  const priority = rows[0];
  const retry = () => { void cases.mutate(); void signals.mutate(); void evidence.mutate(); };
  return <QcFrame>
    <QcState error={cases.error ?? signals.error ?? evidence.error} loading={cases.isLoading} retry={retry} />
    <section className={styles.hero}>
      <div className={styles.overviewLabel}><QcIcon name="sparkle" />QC operational overview · {rows.length} priority items · 26 Oct 2026</div>
      <h1 className={styles.title}>{cases.isLoading ? "Reviewing your QC priorities…" : cases.error ? "QC overview unavailable" : priority ? Number(priority["Shortfall Days"]) > 0 ? "Lot release needs your attention" : text(priority, "Title") : "Your QC workspace is clear"}</h1>
      <p className={styles.description}>{priority ? text(priority, "Summary") : cases.data ? "No exceptions match the selected site." : "Loading source records for the QC overview."} {priority && text(priority, "Impact")}</p>
      {cases.data && <div className={styles.heroMeta}>
        <span className={styles.tag}>{rows.filter(r => r.Kind === "Exception").length} exceptions</span>
        <span className={styles.tag}>{rows.filter(r => r.Kind === "Forecast").length} release risks</span>
        <span className={styles.tag}><ShieldCheck size={14} />{evidence.data ? `${scopedEvidence.filter(r => r.Status === "Verified").length} / ${scopedEvidence.length} evidence items verified` : "Evidence loading…"}</span>
        {priority && <AskQc label="Ask AI about these priorities" context={{ id: `priorities:${site}`, domain: QC_DOMAIN, title: "QC priorities", subtitle: site || "All sites", source: { domain: QC_DOMAIN, dataset: "exceptions", site }, data: { cases: rows } }} />}
      </div>}
    </section>
    <div className={styles.toolbar}>
      <div><h2 className={styles.sectionTitle}>Exceptions &amp; early warnings</h2><p className={styles.hint}>Choose a case to investigate its signals, evidence and next decision.</p></div>
      <label className={styles.filter}>Site<select value={site} onChange={e => setSite(e.target.value)}><option value="">All sites</option>{sites.map(s => <option key={s}>{s}</option>)}</select></label>
    </div>
    <div className={styles.grid}>
      {rows.map(row => <ExceptionCard key={text(row, "Exception ID")} row={row} signals={(signals.data?.rows ?? []).filter(s => s["Exception ID"] === row["Exception ID"])} />)}
      {rows.length > 0 && <section className={styles.card}>
        <div className={styles.cardHeader}><div className={styles.cardHeading}><span className={styles.cardIcon}><ShieldCheck size={22} /></span><div><span className={styles.hint}>Evidence readiness</span><h3 className={styles.cardTitle}>Resolve the gaps behind these decisions</h3></div></div><span className={styles.tag}>{gaps.length} pending</span></div>
        <div className={styles.cardBody}><div className={styles.aiSummary}><QcIcon name="sparkle" /><p>Open the source evidence in each case to see what is missing and who can verify it.</p></div></div>
        <div className={styles.cardTable}><table className={styles.table}><thead><tr><th>Evidence</th><th>Owner</th><th>Case</th></tr></thead><tbody>{gaps.map(r => <tr key={text(r, "Source Record")}><td>{text(r, "Evidence Item")}</td><td>{text(r, "Owner")}</td><td><Link className={styles.textLink} href={caseHref("exception", text(r, "Exception ID"))}>{text(r, "Exception ID")}<ArrowUpRight size={12} /></Link></td></tr>)}</tbody></table></div>
      </section>}
    </div>
  </QcFrame>;
}

function ExceptionCard({ row, signals }: Readonly<{ row: QcRow; signals: QcRow[] }>) {
  const id = text(row, "Exception ID");
  return <article className={styles.card}>
    <div className={styles.cardHeader}>
      <div className={styles.cardHeading}><span className={styles.cardIcon}><QcIcon name="signal" /></span><div><span className={styles.hint}>{text(row, "Kind")} · {text(row, "Site")}</span><h3 className={styles.cardTitle}><Link href={caseHref("exception", id)}>{text(row, "Title")}</Link></h3></div></div>
      <div className={styles.cardActions}><QcTag value={text(row, "Severity")} /><Link href={caseHref("exception", id)} aria-label={`Explore ${id}: ${text(row, "Title")}`}><QcIcon name="chevron" /></Link></div>
    </div>
    <div className={styles.cardBody}><div className={styles.aiSummary}><QcIcon name="sparkle" /><p>{text(row, "Summary")}</p></div></div>
    <div className={styles.cardTable}><table className={styles.table}><thead><tr><th>Element</th><th>Current value</th><th>Expected</th><th>Variation</th><th>Evidence</th></tr></thead><tbody>{signals.map(s => <tr key={text(s, "Source Record")}><td>{text(s, "Element")}</td><td className={styles.numeric}>{signalValue(s)}</td><td>{text(s, "Expected Value")}</td><td>{text(s, "Variation")}</td><td><QcTag value={text(s, "Evidence State")} /></td></tr>)}</tbody></table></div>
    <div className={styles.footer}><span>{text(row, "Lot Number")} · {text(row, "Product")}</span><AskQc context={qcCaseContext(row, "Exception card", { signals })} /></div>
  </article>;
}
