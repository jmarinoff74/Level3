"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ArrowLeft, ChevronRight, FlaskConical } from "lucide-react";
import { useEffect, type ReactNode } from "react";
import { useAuth } from "@/lib/auth";
import { useTheme } from "@/lib/theme-state";
import { ChartPaletteContext } from "@/lib/chart-palette";
import { ChatAwareContainer } from "@/components/ChatAwareContainer";
import { chatOpen, chatPrefill } from "@/lib/chat-bridge";
import { setChatContext, type ChatContext } from "@/lib/chat-context";
import { qcAsset, QC_DARK_CHART_PALETTE } from "./qc-model";
import { QcThemeToggle } from "./QcThemeToggle";
import palette from "./QcPalette.module.css";
import styles from "./QcWorkspace.module.css";

export function QcFrame({ children }: Readonly<{ children: ReactNode }>) {
  const { status, signIn } = useAuth();
  const pathname = usePathname();
  const [theme] = useTheme();
  useEffect(() => { if (status === "unauthenticated") void signIn(window.location.href); }, [status, signIn]);
  if (status !== "authenticated") return <main className={`${palette.palette} ${styles.workspace}`}><div className={styles.empty} role="status">Verifying session…</div></main>;
  return <ChartPaletteContext.Provider value={theme === "dark" ? QC_DARK_CHART_PALETTE : null}><main className={`${palette.palette} ${styles.workspace}`}>
    {["/spaces", "/byop", "/exception"].some(path => pathname?.includes(path)) && <div className={styles.spaceBackdrop} aria-hidden="true">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={qcAsset("space-gradient.png")} alt="" width={1920} height={1117} />
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={qcAsset("space-pattern.png")} alt="" width={1920} height={1117} />
    </div>}
    <ChatAwareContainer><div className={styles.content}>
      <header className={styles.header}>
        <Link href="/qc" className={styles.brand}><span className={styles.brandMark}><FlaskConical size={20} /></span>QC Workspace<span className={styles.workspaceName}>Quality control · Operations</span></Link>
        <div className={styles.headerActions}><nav className={styles.nav} aria-label="QC Workspace">
          {QC_NAV.map(({ href, label }) => <Link key={href} href={href} aria-current={qcSection(pathname) === href ? "page" : undefined}>{label}</Link>)}
        </nav><QcThemeToggle /></div>
      </header>
      {children}
    </div></ChatAwareContainer>
  </main></ChartPaletteContext.Provider>;
}

const QC_NAV = [
  { href: "/qc", label: "Dashboard" }, { href: "/qc/spaces", label: "Spaces" },
  { href: "/qc/reports", label: "My Reports" }, { href: "/qc/byop", label: "BYOP" },
];

function qcSection(pathname: string | null): string {
  const path = (pathname ?? "").replace(/\/$/, "");
  return QC_NAV.slice(1).find(({ href }) => path.endsWith(href) || path.includes(`${href}/`))?.href ?? "/qc";
}

export function AskQc({ context, draft, label = "Ask AI" }: Readonly<{ context: ChatContext; draft?: string; label?: string }>) {
  return <button className={`${styles.button} ${styles.ask}`} onClick={() => { setChatContext(context); if (draft) chatPrefill(draft); else chatOpen(); }}><QcIcon name="agent" />{label}</button>;
}

export function QcIcon({ name }: Readonly<{ name: "signal" | "critical" | "chevron" | "sparkle" | "agent" | "database" | "down" }>) {
  const size = name === "signal" || name === "chevron" ? 24 : name === "database" || name === "down" ? 20 : name === "sparkle" ? 18 : 16;
  // Figma assets retain their native icon dimensions.
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={qcAsset(`${name}.svg`)} alt="" width={size} height={size} className={styles.icon} data-neutral={["signal", "chevron", "database", "down", "agent"].includes(name) || undefined} />;
}

export function QcBreadcrumb({ title, parent }: Readonly<{ title: string; parent?: { href: string; label: string } }>) {
  return <nav className={styles.breadcrumb} aria-label="Breadcrumb">
    <Link href={parent?.href ?? "/qc"} className="inline-flex items-center gap-2"><ArrowLeft size={13} />{parent?.label ?? "Dashboard"}</Link>
    <ChevronRight size={12} /><span>{title}</span>
  </nav>;
}

export function QcState({ error, loading, retry, message = "QC demo data could not be loaded." }: Readonly<{ error?: unknown; loading?: boolean; retry?: () => void; message?: string }>) {
  if (error) return <div className={styles.error} role="alert">{message} {error instanceof Error ? error.message : "Please try again."}
    {retry && <button onClick={retry} className={`${styles.button} ml-3`}>Retry</button>}</div>;
  return loading ? <div className={styles.empty} role="status">Loading QC evidence…</div> : null;
}

export function QcTag({ value }: Readonly<{ value: string }>) {
  const tone = ["Critical", "Blocked", "Overdue", "Incomplete"].includes(value) ? styles.critical
    : ["High", "Pending", "Under review"].includes(value) ? styles.high
      : ["Verified", "Complete"].includes(value) ? styles.verified : ["Supported", "Medium"].includes(value) ? styles.supported : "";
  return <span className={`${styles.tag} ${tone}`}>{value === "Critical" && <QcIcon name="critical" />}{value}</span>;
}
