"use client";

import Link from "next/link";
import { ArrowRight, ArrowUpRight, Clock3, List, ShieldCheck } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useDomainQuery } from "@/lib/use-reporting-api";
import { AskQc, QcFrame, QcIcon, QcState, QcTag } from "./QcFrame";
import { ReleaseEvidenceHeading, ReleaseEvidencePreview } from "./QcReleaseEvidence";
import {
  daysToTarget, featuredRelease, formatDay, number, QC_DOMAIN, releaseCards, releaseDetailHref, releaseFilter,
  releaseSnapshot, text, type QcRow,
} from "./qc-model";
import styles from "./QcWorkspace.module.css";

const BANDS = [
  { key: "Missed", label: "Past target", color: "var(--release-missed)" },
  { key: "Red", label: "Due in 0–10 days", color: "var(--release-soon)" },
  { key: "Amber", label: "Due in 11–20 days", color: "var(--release-upcoming)" },
];

export function QcReleaseHome() {
  const selectedProduct = useSearchParams().get("product") ?? "";
  const listed = useDomainQuery(QC_DOMAIN, { dataset: "release_exceptions", limit: 1000 });
  const all = listed.data?.rows ?? [];
  const products = [...new Set(all.map(row => text(row, "Product")))].sort();
  const product = products.includes(selectedProduct) ? selectedProduct : "";
  const rows = all.filter(row => !product || row.Product === product);
  const featured = featuredRelease(rows);
  const snapshot = releaseSnapshot(rows);
  const batch = featured ? text(featured, "Batch ID") : "";

  return <QcFrame>
    <QcState error={listed.error} message="Release-risk data could not be loaded." retry={() => void listed.mutate()} />
    <section className={styles.releaseHero}>
      <div className={styles.releaseHeroCopy}>
        <div className={styles.overviewLabel}><QcIcon name="sparkle" />QC operational overview</div>
        <h1 className={styles.title}>Batch release overview</h1>
        {listed.data && <p className={styles.description}>{rows.length ? "Review the next release decision and the evidence behind it." : "No open batches are past or within 20 days of their OTIF target in this snapshot."}</p>}
        {listed.data && <div className={styles.heroMeta}>
          <span className={`${styles.tag} ${snapshot?.stale ? styles.high : ""}`}>
            {snapshot?.stale ? <Clock3 size={14} /> : <ShieldCheck size={14} />}
            {snapshot ? `${snapshot.stale ? "Stale batch snapshot" : "Batch snapshot"} · ${snapshot.label}` : "Batch snapshot date unavailable"}
          </span>
          {rows.length > 0 && <AskQc label="Ask AI about release risk" context={{
            id: `odbr:release:${product}`, domain: QC_DOMAIN, title: "Batches at release risk",
            subtitle: product || "All products", source: { domain: QC_DOMAIN, dataset: "release_exceptions" }, data: { batches: rows },
          }} />}
        </div>}
      </div>
      {rows.length > 0 && <ReleaseRiskChart rows={rows} />}
    </section>
    {listed.isLoading && <div className={styles.releaseEvidenceGrid} role="status" aria-label="Loading release exceptions">
      {[0, 1].map(index => <div className={`${styles.card} ${styles.cardSkeleton}`} key={index} />)}
    </div>}
    {listed.data && <section className={styles.releaseFindings} aria-labelledby="release-findings">
      <div className={styles.toolbar}>
        <div>
          <h2 className={styles.sectionTitle} id="release-findings">Release exceptions</h2>
          {featured && <p className={styles.hint}>{number(featured, "Days To Target") >= 0 ? "Next OTIF target" : "Most recently missed OTIF target"} · Batch {batch} · {text(featured, "Product")} · {text(featured, "Stage")}</p>}
        </div>
        <label className={styles.filter}>Product<select value={product} onChange={event => {
          const url = new URL(window.location.href);
          if (event.target.value) url.searchParams.set("product", event.target.value);
          else url.searchParams.delete("product");
          window.history.replaceState(null, "", url);
        }}>
          <option value="">All products</option>{products.map(name => <option key={name}>{name}</option>)}
        </select></label>
      </div>
      {featured && <FeaturedRelease key={batch} row={featured} product={product} />}
      {rows.length > 0 && <ReleaseQueue rows={rows} product={product} />}
    </section>}
  </QcFrame>;
}

function ReleaseRiskChart({ rows }: Readonly<{ rows: QcRow[] }>) {
  const counts = BANDS.map(band => ({ ...band, count: rows.filter(row => row.Band === band.key).length }));
  let angle = 0;
  const stops = counts.map(({ color, count }) => {
    const start = angle;
    angle += count / rows.length * 360;
    return `${color} ${start}deg ${angle}deg`;
  });
  return <figure className={styles.releaseRiskChart}>
    <figcaption>Batches at release risk</figcaption>
    <div className={styles.releaseRiskChartBody}>
      <div className={styles.releaseDonut} style={{ backgroundImage: `conic-gradient(${stops.join(", ")})` }}>
        <div><strong>{rows.length}</strong><span>batches</span></div>
      </div>
      <ul>
        {counts.map(({ color, count, label }) => <li key={label}><span className={styles.releaseLegendDot} style={{ backgroundColor: color }} aria-hidden="true" /><span>{label}</span><strong>{count}</strong></li>)}
      </ul>
    </div>
  </figure>;
}

function FeaturedRelease({ row, product }: Readonly<{ row: QcRow; product: string }>) {
  const batch = text(row, "Batch ID");
  const evidence = useDomainQuery(QC_DOMAIN, { dataset: "release_exception_cards", filters: releaseFilter(batch), limit: 1000 });
  const cards = releaseCards(evidence.data?.rows ?? []);
  return <>
    <QcState error={evidence.error} message={`Evidence for batch ${batch} could not be loaded.`} retry={() => void evidence.mutate()} />
    <div className={`${styles.releaseEvidenceGrid} ${styles.releaseHomeCards}`} data-count={cards.length}>
      {evidence.isLoading && [0, 1].map(index => <div className={`${styles.card} ${styles.cardSkeleton}`} key={index} />)}
      {cards.map(card => <Link key={card.key} href={releaseDetailHref(batch, product, card.key)} prefetch={false} className={`${styles.card} ${styles.releaseEvidenceLink}`}>
        <div className={styles.cardHeader}>
          <ReleaseEvidenceHeading card={card} />
          <div className={styles.cardActions}><QcTag value={card.severity} /><QcIcon name="chevron" /></div>
        </div>
        <div className={styles.releaseCardSummary}>{card.summary}</div>
        <ReleaseEvidencePreview card={card} />
        <span className={styles.releaseCardAction}>View evidence <ArrowRight size={14} aria-hidden="true" /></span>
      </Link>)}
    </div>
    {!cards.length && !evidence.isLoading && <Link href={releaseDetailHref(batch, product)} className={styles.textLink}>Open batch {batch} <ArrowUpRight size={14} /></Link>}
  </>;
}

function ReleaseQueue({ rows, product }: Readonly<{ rows: QcRow[]; product: string }>) {
  return <details className={`${styles.card} ${styles.releaseQueue}`}>
    <summary><List size={19} aria-hidden="true" /><span>Review all batches</span><span className={styles.tag}>{rows.length}</span><QcIcon name="chevron" /></summary>
    <div className={styles.cardTable}><div className={styles.scrollTable} tabIndex={0} role="region" aria-label="Batches at release risk">
      <table className={styles.table}>
        <thead><tr><th>Batch</th><th>Product</th><th>Stage</th><th>OTIF target</th><th>Days to target</th><th>Severity</th><th>Usage decision</th><th>Open deviations</th><th>Open samples</th></tr></thead>
        <tbody>{rows.map(row => {
          const batch = text(row, "Batch ID");
          const days = number(row, "Days To Target");
          return <tr key={batch}>
            <td><Link className={styles.textLink} href={releaseDetailHref(batch, product)} prefetch={false}>{batch}<ArrowUpRight size={12} /></Link></td>
            <td>{text(row, "Product")}</td><td>{text(row, "Stage")}</td><td className={styles.numeric}>{formatDay(text(row, "OTIF Target"))}</td>
            <td className={styles.numeric}><span className={styles.variation} data-tone={days < 0 ? "bad" : "warn"}>{daysToTarget(days)}</span></td>
            <td><QcTag value={text(row, "Severity")} /></td><td>{text(row, "Usage Decision")}</td>
            <td className={styles.numeric}>{number(row, "Open Deviations")}</td><td className={styles.numeric}>{number(row, "Open Samples")}</td>
          </tr>;
        })}</tbody>
      </table>
    </div></div>
  </details>;
}
