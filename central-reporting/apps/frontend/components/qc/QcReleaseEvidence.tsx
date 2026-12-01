import { ClipboardCheck, FlaskConical, GitPullRequest, Truck } from "lucide-react";
import { QcIcon, QcTag } from "./QcFrame";
import { number, text, type QcReleaseCard } from "./qc-model";
import styles from "./QcWorkspace.module.css";

const EVIDENCE = {
  gates: { label: "Release gates", Icon: ClipboardCheck },
  deviations: { label: "Deviations", Icon: GitPullRequest },
  tests: { label: "QC samples", Icon: FlaskConical },
  shipments: { label: "Shipments", Icon: Truck },
};

export function ReleaseEvidenceHeading({ card, level = 3 }: Readonly<{ card: QcReleaseCard; level?: 2 | 3 }>) {
  const evidence = EVIDENCE[card.key as keyof typeof EVIDENCE];
  const Heading = level === 2 ? "h2" : "h3";
  const title = card.key === "gates" ? card.title.replace(/^Lot on hold: /, "") : card.title;
  return <div className={styles.cardHeading}>
    <span className={styles.cardIcon}>{evidence ? <evidence.Icon size={17} aria-hidden="true" /> : <QcIcon name="signal" />}</span>
    <div><span className={styles.hint}>{evidence?.label ?? "Release evidence"}</span><Heading className={styles.cardTitle}>{title}</Heading></div>
  </div>;
}

export function ReleaseSampleBars({ card, limit }: Readonly<{ card: QcReleaseCard; limit: number }>) {
  const lines = card.lines.filter(line => number(line, "Current") > 0).slice(0, limit);
  if (!lines.length) return null;
  const max = Math.max(...lines.map(line => number(line, "Current")));
  return <figure className={styles.releaseSampleChart}>
    <figcaption>{lines.length < card.lines.length ? "Largest open sample groups" : "Open samples by analysis and status"}</figcaption>
    <ul>
      {lines.map(line => {
        const count = number(line, "Current");
        return <li key={text(line, "Line")}>
          <span className={styles.releaseBarLabel}>{text(line, "Element")} <small>· {text(line, "State")}</small></span>
          <span className={styles.releaseBarTrack} aria-hidden="true"><span style={{ width: `${count / max * 100}%` }} /></span>
          <strong>{count}</strong>
        </li>;
      })}
    </ul>
  </figure>;
}

export function ReleaseEvidencePreview({ card }: Readonly<{ card: QcReleaseCard }>) {
  if (card.key === "tests") return <ReleaseSampleBars card={card} limit={3} />;
  const lines = card.key === "gates"
    ? [...card.lines.filter(line => line.State !== "Complete"), ...card.lines.filter(line => line.State === "Complete")]
    : card.lines;
  return <ul className={styles.releasePreview}>
    {lines.slice(0, 3).map(line => <li key={text(line, "Line")}>
      <span><strong>{text(line, "Element")}</strong><small>{card.key === "shipments" ? `Decision by ${text(line, "Expected")}` : text(line, "Current")}</small></span>
      {card.key === "shipments" ? <span className={styles.tag}>{text(line, "State")}</span> : <QcTag value={text(line, "State")} />}
    </li>)}
  </ul>;
}
