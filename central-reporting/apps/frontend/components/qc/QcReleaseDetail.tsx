"use client";

import Link from "next/link";
import { Clock3, Loader2 } from "lucide-react";
import { useEffect } from "react";
import { useDomainQuery } from "@/lib/use-reporting-api";
import type { ChatContext } from "@/lib/chat-context";
import { AskQc, QcBreadcrumb, QcFrame, QcIcon, QcState, QcTag } from "./QcFrame";
import { ReleaseEvidenceHeading, ReleaseSampleBars } from "./QcReleaseEvidence";
import { daysToTarget, formatDay, number, QC_DOMAIN, releaseCards, releaseFilter, releaseFreshness, releaseHomeHref, text, type QcReleaseCard } from "./qc-model";
import styles from "./QcWorkspace.module.css";

/** One live ODBR batch at release risk, laid out as the Figma exception overview. */
export function QcReleaseDetail({ batch, evidence, product = "" }: Readonly<{ batch: string; evidence?: string; product?: string }>) {
  const filters = releaseFilter(batch);
  const listed = useDomainQuery(QC_DOMAIN, { dataset: "release_exceptions", filters });
  const cardRows = useDomainQuery(QC_DOMAIN, { dataset: "release_exception_cards", filters, limit: 1000 });
  const summary = useDomainQuery(QC_DOMAIN, { dataset: "release_exception_summary", filters });
  const row = listed.data?.rows[0];
  const cards = releaseCards(cardRows.data?.rows ?? []);
  const evidenceReady = cards.some(card => card.key === evidence);
  const headline = summary.data?.rows[0];
  const freshness = releaseFreshness(text(headline ?? row ?? {}, "Loaded At"));
  const home = releaseHomeHref(product);
  useEffect(() => {
    if (!evidenceReady) return;
    const target = document.getElementById(`release-evidence-${evidence}`);
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: "start" });
  }, [batch, evidence, evidenceReady]);
  const context: ChatContext = {
    id: `odbr:${batch}`, domain: QC_DOMAIN, title: headline ? text(headline, "Title") : `Batch ${batch}`,
    subtitle: `Batch ${batch}${row ? ` · ${text(row, "Product")} ${text(row, "Stage")}` : ""} · ODBR`,
    source: { domain: QC_DOMAIN, dataset: "release_exception_cards", filters },
    data: { batch: row, cards: cardRows.data?.rows },
  };
  const retry = () => { void listed.mutate(); void cardRows.mutate(); void summary.mutate(); };
  return <QcFrame>
    <QcBreadcrumb title={`Batch ${batch}`} parent={{ href: home, label: "Dashboard" }} />
    <QcState error={cardRows.error ?? listed.error} message="Batch evidence could not be loaded." retry={retry} />
    <section className={styles.hero} aria-busy={summary.isLoading && !row}>
      {headline ? <>
        <div className={styles.overviewLabel}><QcIcon name="sparkle" />{headline.Basis === "model" ? "AI operational overview" : "Release evidence"} · Batch {batch}</div>
        <h1 className={styles.title}>{text(headline, "Title")}</h1>
        <p className={styles.description}>{text(headline, "Summary")}</p>
      </> : row || summary.error || !summary.isLoading ? <>
        <div className={styles.overviewLabel}><QcIcon name="sparkle" />Release evidence · Batch {batch}</div>
        <h1 className={styles.title}>{row ? `${text(row, "Product")} batch ${batch}` : "Release exceptions"}</h1>
      </> : <div className={styles.thinking} role="status">
        <span><Loader2 size={16} className="animate-spin" />Thinking…</span>
        {[96, 62, 34, 92, 52].map((width, i) => <i key={i} style={{ width: `${width}%` }} data-tone={i % 3 === 0 ? "warm" : "cool"} />)}
      </div>}
      {(headline || row) && <div className={styles.heroMeta}>
        {headline && <span className={styles.tag}>Sources: {text(headline, "Sources")}</span>}
        {row && <span className={styles.tag}>OTIF target {formatDay(text(row, "OTIF Target"))} · {daysToTarget(number(row, "Days To Target"))}</span>}
        {freshness && <span className={`${styles.tag} ${freshness.stale ? styles.high : ""}`}><Clock3 size={14} />{freshness.stale ? "Stale batch snapshot" : "Batch snapshot"} · {freshness.label}</span>}
        <AskQc context={context} />
      </div>}
    </section>
    {!cardRows.isLoading && !cardRows.error && !cards.length && <div className={styles.empty}>Batch {batch} has no release exceptions in ODBR. <Link href={home} className={styles.textLink}>Return to Dashboard</Link></div>}
    <div className={styles.releaseEvidenceGrid}>
      {cardRows.isLoading && [0, 1].map(i => <div key={i} className={`${styles.card} ${styles.cardSkeleton}`} aria-hidden="true" />)}
      {cards.map(card => <ReleaseCard key={card.key} card={card} selected={evidence === card.key} />)}
    </div>
  </QcFrame>;
}

const PLAIN_LAST = new Set(["shipments"]);

function ReleaseCard({ card, selected }: Readonly<{ card: QcReleaseCard; selected: boolean }>) {
  return <article id={`release-evidence-${card.key}`} tabIndex={-1} data-selected={selected} className={`${styles.card} ${styles.releaseEvidenceTarget}`}>
    <div className={styles.cardHeader}>
      <ReleaseEvidenceHeading card={card} level={2} />
      <QcTag value={card.severity} />
    </div>
    <div className={styles.cardBody}><div className={styles.aiSummary}><QcIcon name="sparkle" /><p>{card.summary}</p></div></div>
    {card.key === "tests" && <ReleaseSampleBars card={card} limit={6} />}
    <div className={styles.cardTable}><div className={`${styles.scrollTable} ${styles.cardScroll}`} tabIndex={0} role="region" aria-label={`${card.title}, scrollable`}><table className={styles.table}>
      <thead><tr>{card.headers.map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{card.lines.map(line => <tr key={text(line, "Line")}>
        <td className={styles.elementCell} title={text(line, "Element")}>{text(line, "Element")}</td>
        <td>{text(line, "Current")}</td>
        <td>{text(line, "Expected")}</td>
        <td className={styles.numeric}><span className={styles.variation} data-tone={text(line, "Variation Tone")}>{text(line, "Variation")}</span></td>
        <td>{PLAIN_LAST.has(card.key) ? text(line, "State") : <QcTag value={text(line, "State")} />}</td>
      </tr>)}</tbody>
    </table></div></div>
  </article>;
}
